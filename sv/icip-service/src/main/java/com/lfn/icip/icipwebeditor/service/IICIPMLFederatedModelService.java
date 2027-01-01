package com.lfn.icip.icipwebeditor.service;

import java.util.List;


import org.springframework.data.domain.Pageable;
import com.lfn.icip.icipwebeditor.model.ICIPMLFederatedModel;
import com.lfn.icip.icipwebeditor.model.ICIPMLFederatedModelDS;
import com.lfn.icip.icipwebeditor.model.dto.ICIPDatasourceFilterDTO;
import com.lfn.icip.icipwebeditor.model.dto.ICIPMLFederatedModelDTO;

public interface IICIPMLFederatedModelService {


	List<ICIPMLFederatedModelDTO>   getAllModelsByOrganisation(String org ,Pageable pageable, String filter);
	 
	ICIPMLFederatedModelDS  getModelByModelId(int fedId, String project);

    ICIPMLFederatedModelDTO  updateModel(ICIPMLFederatedModelDTO fedModeDTO);

	List<ICIPMLFederatedModelDS> getAllOptionalModelsByOrg(String org, String dataSources, String searchInput, Pageable paginate);

	Long getAllModelsCountByOrganisationOptionals(String org, String dataSources, String searchInput);
	
	public List<ICIPDatasourceFilterDTO> getModelFilters(String org);

	ICIPMLFederatedModel savemodel(ICIPMLFederatedModel model);

	/** Sets only the {@code attributes} JSON of a model (the bucket/path/object the Model Path is read from). */
	boolean updateAttributes(Integer modelId, String attributes);

	List<ICIPMLFederatedModelDTO> getAllModelsByOrganisation(String org);

	List<ICIPMLFederatedModelDTO> getModelByFedModelNameAndOrg(String fedName, String org);
	
	void deleteModel(int modelId,String organisation);


     
}

